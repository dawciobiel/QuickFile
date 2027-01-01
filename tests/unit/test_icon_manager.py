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
from unittest.mock import MagicMock

from PyQt6.QtGui import QAction

from panels.function_key_panel import FunctionKeyPanel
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


def test_menu_icon_map_covers_compare_and_exit(qapp):
    icon_map = MenuPanel.__new__(MenuPanel)._create_icon_map()

    assert "file.compare" in icon_map
    assert "file.exit" in icon_map
    assert "file.relaunch_admin" in icon_map


def test_function_key_help_button_has_an_icon(qapp):
    main_window = MagicMock()
    main_window.theme_manager.get_current_theme_data.return_value = {
        "icon_color": "#ffffff"
    }

    panel = FunctionKeyPanel(main_window, {})
    help_button = panel.layout.itemAt(0).widget()

    assert not help_button.icon().isNull()


def test_function_key_compare_and_exit_buttons_use_the_action_icons(qapp):
    main_window = MagicMock()
    main_window.theme_manager.get_current_theme_data.return_value = {
        "icon_color": "#ffffff"
    }
    compare = QAction("Compare")
    compare.setIcon(
        get_colorized_icon(
            get_resource_path("icons/fonts.google.com/join.svg"), "#ffffff"
        )
    )
    exit_action = QAction("Exit")
    exit_action.setIcon(
        get_colorized_icon(
            get_resource_path("icons/fonts.google.com/exit.svg"), "#ffffff"
        )
    )

    panel = FunctionKeyPanel(
        main_window, {"file.compare": compare, "file.exit": exit_action}
    )
    buttons = [
        panel.layout.itemAt(index).widget()
        for index in range(panel.layout.count())
    ]

    assert not buttons[-2].icon().isNull()
    assert not buttons[-1].icon().isNull()


def test_every_menu_action_has_an_icon(main_window, qapp):
    window, _env = main_window

    missing = [
        action_id
        for action_id, action in window.menu_panel.actions.items()
        if action.icon().isNull()
    ]

    assert missing == []


def test_plugin_menu_actions_have_icons(main_window, qapp):
    window, _env = main_window

    by_text = {
        action.text(): action
        for action in window.menu_panel.file_menu.actions()
    }

    for text in ("Split File...", "Join Files..."):
        assert text in by_text, sorted(by_text)
        assert not by_text[text].icon().isNull(), text


def test_action_icons_follow_the_theme(main_window, qapp):
    window, _env = main_window
    window.theme_manager.apply_theme("dark")

    colours = visible_pixels(window.menu_panel.actions["view.refresh"].icon())

    assert colours
    assert all(colour.lightness() > 180 for colour in colours)


def test_function_key_icons_follow_the_theme(main_window, qapp):
    window, _env = main_window
    window.theme_manager.apply_theme("dark")

    panel = window.function_keys_panel
    buttons = [
        panel.layout.itemAt(index).widget()
        for index in range(panel.layout.count())
    ]

    for button in (buttons[0], buttons[-2], buttons[-1]):
        colours = visible_pixels(button.icon())
        assert colours
        assert all(colour.lightness() > 180 for colour in colours)


def test_version_history_action_has_a_bundled_icon(qapp):
    icon_map = MenuPanel.__new__(MenuPanel)._create_icon_map()

    assert "operations.versions" in icon_map
    assert os.path.isfile(icon_map["operations.versions"])


def test_version_history_has_a_shortcut_entry_in_both_profiles():
    import json

    from utils.resource_path import get_resource_path

    for profile in ("default.json", "explorer_like.json"):
        path = get_resource_path(f"config/shortcuts/{profile}")
        with open(path, encoding="utf-8") as handle:
            shortcuts = json.load(handle)
        assert "operations.versions" in shortcuts
