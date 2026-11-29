# Copyright (C) 2025 Dawid Bielecki
# This file is part of QuickFile and is licensed under the GPLv3.
# See LICENSE file for details.

"""SVG action icons must reach the toolbar and the menus.

The icon helper used ``QPixmap.loadFromData(..., "svg")``, which needs the Qt
SVG image-format plugin. That plugin is not part of every Qt build, so the
helper returned empty icons while ``QSvgRenderer`` worked. These tests render
through ``QSvgRenderer`` and cover every bundled action icon.
"""

import os
from pathlib import Path

from panels.menu_panel import MenuPanel
from utils.icon_manager import get_colorized_icon
from utils.resource_path import get_resource_path


def visible_pixels(icon, size=24):
    image = icon.pixmap(size, size).toImage()
    return [
        image.pixelColor(x, y)
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha() > 0
    ]


def test_a_bundled_svg_renders_an_icon(qapp):
    path = get_resource_path("icons/fonts.google.com/refresh.svg")

    icon = get_colorized_icon(path, "#ecf0f1")

    assert not icon.isNull()
    assert icon.availableSizes()
    assert visible_pixels(icon)


def test_the_icon_uses_the_requested_colour(qapp, tmp_path):
    svg = tmp_path / "square.svg"
    svg.write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        '<rect x="2" y="2" width="20" height="20" fill="#000000"/>'
        "</svg>",
        encoding="utf-8",
    )

    icon = get_colorized_icon(str(svg), "#ff0000")
    colour = icon.pixmap(24, 24).toImage().pixelColor(12, 12)

    assert colour.alpha() > 0
    assert colour.red() > 200
    assert colour.green() < 50
    assert colour.blue() < 50


def test_every_menu_action_icon_renders(qapp):
    icon_map = MenuPanel.__new__(MenuPanel)._create_icon_map()

    assert icon_map
    for action_id, path in icon_map.items():
        assert os.path.isfile(path), (action_id, path)
        icon = get_colorized_icon(path, "#ecf0f1")
        assert not icon.isNull(), action_id
        assert icon.availableSizes(), action_id


def test_every_bundled_google_icon_renders(qapp):
    icons_dir = Path(get_resource_path("icons/fonts.google.com"))

    for path in sorted(icons_dir.glob("*.svg")):
        icon = get_colorized_icon(str(path), "#ecf0f1")
        assert not icon.isNull(), path.name
        assert icon.availableSizes(), path.name


def test_a_missing_icon_is_empty(qapp, tmp_path):
    icon = get_colorized_icon(str(tmp_path / "missing.svg"), "#ffffff")

    assert icon.isNull()
