# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""File-list icons follow the type group of an entry.

Specification: ``docs/architecture/file-browser/file-icons.md``.

The flat view used one generic icon for every file. It now picks an icon from
the group catalog (tests, code, documents, images, video, audio, archives,
binaries, other) and tints it with the theme ``icon_color``.
"""

import importlib
import json
import os
import sys
from unittest.mock import MagicMock

import pytest
from PyQt6.QtCore import Qt

from tests.plugin_helpers import get_latest_plugin_path


@pytest.fixture(scope="module")
def flat_view_module():
    plugin_dir = get_latest_plugin_path("org.quickfile", "flat_view")
    sys.path.insert(0, plugin_dir)
    try:
        yield importlib.import_module("flat_view")
    finally:
        sys.path.remove(plugin_dir)
        sys.modules.pop("flat_view", None)
        sys.modules.pop("file_icons", None)


@pytest.fixture
def provider(flat_view_module):
    return flat_view_module.FileTypeIconProvider()


@pytest.mark.parametrize(
    ("name", "expected_group"),
    [
        ("main.py", "code"),
        ("Makefile", "code"),
        ("README.md", "documents"),
        ("photo.PNG", "images"),
        ("movie.mkv", "video"),
        ("song.flac", "audio"),
        ("backup.tar.gz", "archives"),
        ("libfoo.so", "binaries"),
        ("test_widget.py", "tests"),
        ("widget_test.py", "tests"),
        ("test_photo.png", "images"),
        ("mystery.xyz", "other"),
    ],
)
def test_file_name_selects_the_type_group(provider, name, expected_group):
    assert provider.group_for(name) == expected_group


def test_directories_use_the_folder_group(provider):
    assert provider.group_for("photos", is_dir=True) == "folder"


def test_every_group_has_a_distinct_icon(provider):
    icon_names = list(provider.icon_names.values())

    assert len(icon_names) == len(set(icon_names))


def test_every_configured_icon_file_exists(provider):
    for icon_name in provider.icon_names.values():
        icon_path = os.path.join(provider.icons_dir, f"{icon_name}.svg")
        assert os.path.isfile(icon_path), icon_path


def test_every_group_returns_a_visible_icon(provider, qapp):
    for group in provider.icon_names:
        assert not provider.icon_for_group(group).isNull(), group


def test_theme_colour_tints_the_icon(provider, qapp):
    provider.set_color("#ff0000")

    image = provider.icon_for_group("code").pixmap(16, 16).toImage()
    visible = [
        image.pixelColor(x, y)
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha() > 0
    ]

    assert visible
    assert all(
        colour.red() > colour.green() and colour.red() > colour.blue()
        for colour in visible
    )


def test_model_returns_icons_for_files(flat_view_module, qapp, tmp_path):
    (tmp_path / "main.py").write_text("print('hello')\n", encoding="utf-8")
    (tmp_path / "movie.mkv").write_bytes(b"")

    model = flat_view_module.FlatFileSystemModel(
        parent=None,
        show_dot_files=True,
        file_permissions_display_mode="symbolic",
        show_uid_column=True,
        show_gid_column=True,
        settings_manager=MagicMock(),
        theme_manager=None,
    )
    model.set_current_path(str(tmp_path))

    icons = {}
    for row in range(model.rowCount()):
        index = model.index(row, 0)
        icons[model.fileName(index)] = model.data(
            index, Qt.ItemDataRole.DecorationRole
        )

    assert not icons["main.py"].isNull()
    assert not icons["movie.mkv"].isNull()
    assert icons["main.py"].pixmap(16, 16).toImage() != icons[
        "movie.mkv"
    ].pixmap(16, 16).toImage()


def test_catalog_is_valid_json(flat_view_module):
    plugin_dir = os.path.dirname(flat_view_module.__file__)
    with open(
        os.path.join(plugin_dir, "file_type_groups.json"), encoding="utf-8"
    ) as handle:
        catalog = json.load(handle)

    assert catalog["version"] == 1
    assert {group["name"] for group in catalog["groups"]} >= {
        "tests",
        "code",
        "documents",
        "images",
        "video",
        "audio",
        "archives",
        "binaries",
    }
